import io
import json
import zipfile

import pytest

from app.models import Entry, EntrySource
from app.services.dayone_import import (
    _location_from_dayone_dict,
    import_entry,
    run_import_job,
    split_title_body,
    strip_dayone_moment_markers,
)
from tests.factories import make_jpeg_bytes


# --- text mapping (JSON -> title/body) --------------------------------------


def test_strip_dayone_moment_marker():
    text = "Uitje\n\n![](dayone-moment://00000000000000000000000000000001)\n\nRest van de tekst"
    assert strip_dayone_moment_markers(text) == "Uitje\n\nRest van de tekst"


def test_split_title_body_basic():
    title, body = split_title_body("Titelregel\n\nDe rest van het verhaal.")
    assert title == "Titelregel"
    assert body == "De rest van het verhaal."


def test_split_title_body_strips_moment_marker_before_splitting():
    text = "Uitje\n\n![](dayone-moment://abc)\n\nDoor het bos..."
    title, body = split_title_body(text)
    assert title == "Uitje"
    assert body == "Door het bos..."


def test_split_title_body_empty_text_has_no_title():
    title, body = split_title_body("")
    assert title == ""
    assert body == ""


def test_split_title_body_single_line_has_empty_body():
    title, body = split_title_body("Alleen een titel")
    assert title == "Alleen een titel"
    assert body == ""


def test_unescape_dayone_markdown_reverses_common_escapes():
    from app.services.dayone_import import unescape_dayone_markdown

    assert unescape_dayone_markdown(r"Brood, kaas en e\.\.\.") == "Brood, kaas en e..."
    assert unescape_dayone_markdown(r"Cafe De\-Hoek") == "Cafe De-Hoek"
    assert unescape_dayone_markdown(r"\*niet\* een bullet") == "*niet* een bullet"
    assert unescape_dayone_markdown("geen backslashes hier") == "geen backslashes hier"


def test_split_title_body_unescapes_markdown_after_stripping_moment_markers():
    text = "Koffie met appeltaart en slagroom op het terras bij de ha\\.\\.\\.\n\nCafe De\\-Hoek"
    title, body = split_title_body(text)
    assert title == "Koffie met appeltaart en slagroom op het terras bij de ha..."
    assert body == "Cafe De-Hoek"


def test_country_code_for_name_handles_common_variants():
    from app.services.dayone_import import country_code_for_name

    assert country_code_for_name("Thailand") == "th"
    assert country_code_for_name("Netherlands") == "nl"
    assert country_code_for_name("The Netherlands") == "nl"
    assert country_code_for_name("United States") == "us"
    assert country_code_for_name(None) is None
    assert country_code_for_name("Not A Real Country XYZ") is None


# --- import_entry() against a synthetic in-memory export -------------------


def _make_zip(entries: list[dict], photos: dict[str, bytes] | None = None) -> zipfile.ZipFile:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("Export.json", json.dumps({"metadata": {}, "entries": entries}))
        for name, data in (photos or {}).items():
            zf.writestr(f"photos/{name}", data)
    buf.seek(0)
    return zipfile.ZipFile(buf)


def _entry_json(**overrides) -> dict:
    base = {
        "uuid": "22222222222222222222222222222222",
        "creationDate": "2024-05-01T12:00:00Z",
        "timeZone": "Europe/Amsterdam",
        "text": "Uitje\n\nEen lange wandeling door het bos",
        "isAllDay": False,
        "isPinned": False,
        "starred": False,
        "duration": 0,
        "photos": [],
    }
    base.update(overrides)
    return base


def test_import_entry_creates_entry_with_title_and_body(db_session, text_journal):
    zf = _make_zip([])
    result = import_entry(db_session, text_journal.id, _entry_json(), zf)

    assert result.created is True
    entry = db_session.get(Entry, result.entry_id)
    assert entry.title == "Uitje"
    assert entry.body == "Een lange wandeling door het bos"
    assert entry.timezone == "Europe/Amsterdam"
    assert entry.source == EntrySource.IMPORT
    assert entry.day_one_uuid == "22222222222222222222222222222222"


def test_import_entry_is_idempotent(db_session, text_journal):
    zf = _make_zip([])
    entry_json = _entry_json()

    first = import_entry(db_session, text_journal.id, entry_json, zf)
    second = import_entry(db_session, text_journal.id, entry_json, zf)

    assert first.created is True
    assert second.created is False
    assert second.entry_id == first.entry_id
    assert db_session.query(Entry).count() == 1


def test_import_entry_uses_dayone_location_without_calling_photon(db_session, text_journal):
    entry_json = _entry_json(
        location={
            "latitude": 52.09069442749023,
            "longitude": 5.121310234069824,
            "placeName": "Voorbeeldmuseum",
            "localityName": "Utrecht",
            "country": "Nederland",
        }
    )
    zf = _make_zip([])

    # No respx mock registered — this must NOT touch the network at all.
    result = import_entry(db_session, text_journal.id, entry_json, zf)

    entry = db_session.get(Entry, result.entry_id)
    assert entry.location is not None
    assert entry.location.locality == "Utrecht"
    assert "Voorbeeld" in entry.location.display_name


def test_import_entry_matches_photo_by_md5_and_type_not_filename(db_session, photo_journal):
    photo_bytes = make_jpeg_bytes()
    zf = _make_zip([], photos={"11111111111111111111111111111111.jpeg": photo_bytes})

    entry_json = _entry_json(
        photos=[
            {
                "identifier": "00000000000000000000000000000001",
                "md5": "11111111111111111111111111111111",
                "type": "jpeg",
                "filename": "IMG_0001.WEBP",  # deliberately mismatched, like the real export
                "date": "2024-05-01T12:00:00Z",
                "width": 617,
                "height": 800,
                "orderInEntry": 0,
            }
        ]
    )

    result = import_entry(db_session, photo_journal.id, entry_json, zf)
    entry = db_session.get(Entry, result.entry_id)

    assert len(entry.photos) == 1
    photo = entry.photos[0]
    assert photo.day_one_md5 == "11111111111111111111111111111111"
    assert photo.mime_type == "image/jpeg"
    assert photo.taken_at.strftime("%Y-%m-%d") == "2024-05-01"


def test_import_entry_missing_photo_in_zip_is_skipped_not_fatal(db_session, photo_journal):
    zf = _make_zip([])  # zip has no photos/ member at all
    entry_json = _entry_json(
        photos=[{"identifier": "x", "md5": "deadbeef", "type": "jpeg", "filename": "a.jpg", "date": None}]
    )

    result = import_entry(db_session, photo_journal.id, entry_json, zf)

    entry = db_session.get(Entry, result.entry_id)
    assert entry.photos == []  # skipped, but the entry itself still imported


def test_location_from_dayone_dict_returns_none_without_coordinates(db_session):
    assert _location_from_dayone_dict(db_session, {"placeName": "Ergens"}) is None


def test_location_from_dayone_dict_resolves_country_code_from_name(db_session):
    loc = _location_from_dayone_dict(
        db_session, {"latitude": 13.75, "longitude": 100.5, "country": "Thailand", "localityName": "Bangkok"}
    )
    assert loc is not None
    assert loc.country == "Thailand"
    assert loc.country_code == "th"


# --- full background job (run_import_job) via a synthetic export -----------


def test_run_import_job_end_to_end(db_session, test_session_factory, text_journal, tmp_path):
    entries = [
        _entry_json(uuid="uuid-1", text="Eerste\n\nTekst een"),
        _entry_json(uuid="uuid-2", text="Tweede\n\nTekst twee", creationDate="2024-05-02T09:00:00Z"),
    ]
    zip_bytes = io.BytesIO()
    with zipfile.ZipFile(zip_bytes, "w") as zf:
        zf.writestr("Export.json", json.dumps({"metadata": {}, "entries": entries}))
    zip_path = tmp_path / "export.zip"
    zip_path.write_bytes(zip_bytes.getvalue())

    from app.models import ImportJob, User

    db_session.add(User(username="admin", password_hash="x"))
    job = ImportJob(journal_id=text_journal.id, source_filename="export.zip", status="pending")
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    run_import_job(job.id, zip_path, test_session_factory)

    db_session.refresh(job)
    assert job.status == "done"
    assert job.total_entries == 2
    assert job.processed_entries == 2
    assert job.failed_entries == 0
    assert db_session.query(Entry).count() == 2
    assert not zip_path.exists()  # staged upload is cleaned up afterwards


def test_run_import_job_continues_after_one_bad_entry(db_session, test_session_factory, photo_journal, tmp_path):
    # This entry's photo has a matching zip member, but the bytes aren't a
    # real image — store_photo() raises trying to decode it, which must fail
    # only this one entry, not the whole job.
    broken_entry = _entry_json(
        uuid="uuid-broken",
        photos=[{"identifier": "x", "md5": "notarealimage", "type": "jpeg", "filename": "bad.jpg", "date": None}],
    )
    good_entry = _entry_json(uuid="uuid-good", text="Werkt gewoon")

    zip_bytes = io.BytesIO()
    with zipfile.ZipFile(zip_bytes, "w") as zf:
        zf.writestr("Export.json", json.dumps({"metadata": {}, "entries": [broken_entry, good_entry]}))
        zf.writestr("photos/notarealimage.jpeg", b"this is not a jpeg at all")
    zip_path = tmp_path / "export.zip"
    zip_path.write_bytes(zip_bytes.getvalue())

    from app.models import ImportJob, User

    db_session.add(User(username="admin", password_hash="x"))
    job = ImportJob(journal_id=photo_journal.id, source_filename="export.zip", status="pending")
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    run_import_job(job.id, zip_path, test_session_factory)

    db_session.refresh(job)
    assert job.processed_entries == 2
    assert job.failed_entries == 1
    assert job.status == "done_with_errors"
    # the one good entry still made it in despite the other one failing
    assert db_session.query(Entry).filter_by(day_one_uuid="uuid-good").count() == 1
    assert job.warnings == [{"type": "failed", "entry_title": "Uitje", "error": job.warnings[0]["error"]}]
    assert "notarealimage" in job.warnings[0]["error"] or job.warnings[0]["error"]  # non-empty, some PIL error


def test_run_import_job_records_missing_photo_warnings(db_session, test_session_factory, photo_journal, tmp_path):
    # The JSON references a photo, but no zip member exists for it — the
    # entry still imports (just without that photo), and it should show up
    # as a visible warning rather than only a server log line.
    entry_json = _entry_json(
        uuid="uuid-missing-photo",
        text="Titel\n\nBody",
        photos=[{"identifier": "x", "md5": "ghost", "type": "jpeg", "filename": "ghost.jpg", "date": None}],
    )
    zip_bytes = io.BytesIO()
    with zipfile.ZipFile(zip_bytes, "w") as zf:
        zf.writestr("Export.json", json.dumps({"metadata": {}, "entries": [entry_json]}))
    zip_path = tmp_path / "export.zip"
    zip_path.write_bytes(zip_bytes.getvalue())

    from app.models import ImportJob, User

    db_session.add(User(username="admin", password_hash="x"))
    job = ImportJob(journal_id=photo_journal.id, source_filename="export.zip", status="pending")
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    run_import_job(job.id, zip_path, test_session_factory)

    db_session.refresh(job)
    assert job.status == "done"  # a missing photo is a warning, not a failure
    assert job.failed_entries == 0
    entry = db_session.query(Entry).filter_by(day_one_uuid="uuid-missing-photo").one()
    assert job.warnings == [
        {
            "type": "missing_photos",
            "entry_id": entry.id,
            "entry_title": "Titel",
            "missing_photo_count": 1,
            "missing_photos": [{"md5": "ghost", "filename": "ghost.jpg", "type": "jpeg"}],
        }
    ]


def test_run_import_job_missing_photo_warning_lists_every_photo(db_session, test_session_factory, photo_journal, tmp_path):
    # Multiple missing photos on one entry must each show up individually, not just as a count, and
    # the type gets lowercased so it matches the actual on-disk extension.
    entry_json = _entry_json(
        uuid="uuid-multi-missing",
        text="# Diner",
        photos=[
            {"identifier": "a", "md5": "aaa", "type": "JPEG", "filename": "a.jpg", "date": None},
            {"identifier": "b", "md5": "bbb", "type": "png", "filename": "b.png", "date": None},
        ],
    )
    zip_bytes = io.BytesIO()
    with zipfile.ZipFile(zip_bytes, "w") as zf:
        zf.writestr("Export.json", json.dumps({"metadata": {}, "entries": [entry_json]}))
    zip_path = tmp_path / "export.zip"
    zip_path.write_bytes(zip_bytes.getvalue())

    from app.models import ImportJob, User

    db_session.add(User(username="admin", password_hash="x"))
    job = ImportJob(journal_id=photo_journal.id, source_filename="export.zip", status="pending")
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    run_import_job(job.id, zip_path, test_session_factory)

    db_session.refresh(job)
    assert job.warnings[0]["missing_photo_count"] == 2
    assert job.warnings[0]["missing_photos"] == [
        {"md5": "aaa", "filename": "a.jpg", "type": "jpeg"},
        {"md5": "bbb", "filename": "b.png", "type": "png"},
    ]


# --- import API endpoint -----------------------------------------------------


def test_start_import_requires_existing_journal(authed_client):
    zip_bytes = io.BytesIO()
    with zipfile.ZipFile(zip_bytes, "w") as zf:
        zf.writestr("Export.json", json.dumps({"metadata": {}, "entries": []}))

    r = authed_client.post(
        "/api/import/dayone",
        data={"journal_id": "999999"},
        files={"file": ("export.zip", zip_bytes.getvalue(), "application/zip")},
    )
    assert r.status_code == 404


def test_start_import_runs_synchronously_in_test_client_and_lists_job(authed_client, text_journal):
    entries = [_entry_json(uuid="sync-1")]
    zip_bytes = io.BytesIO()
    with zipfile.ZipFile(zip_bytes, "w") as zf:
        zf.writestr("Export.json", json.dumps({"metadata": {}, "entries": entries}))

    r = authed_client.post(
        "/api/import/dayone",
        data={"journal_id": str(text_journal.id)},
        files={"file": ("export.zip", zip_bytes.getvalue(), "application/zip")},
    )
    assert r.status_code == 202
    job_id = r.json()["id"]

    status_r = authed_client.get(f"/api/import/{job_id}")
    assert status_r.status_code == 200
    assert status_r.json()["status"] == "done"
    assert status_r.json()["processed_entries"] == 1

    list_r = authed_client.get("/api/import")
    assert any(j["id"] == job_id for j in list_r.json())


# --- JSON-only import (photos pre-placed on disk instead of in a .zip) ------


def test_directory_photo_source_reads_matching_files(tmp_path):
    from app.services.dayone_import import DirectoryPhotoSource

    photos_dir = tmp_path / "photos"
    photos_dir.mkdir()
    (photos_dir / "abc123.jpeg").write_bytes(b"fake-jpeg-bytes")

    source = DirectoryPhotoSource(tmp_path)
    assert source.read("photos/abc123.jpeg") == b"fake-jpeg-bytes"


def test_directory_photo_source_raises_keyerror_like_a_zip_for_missing_files(tmp_path):
    from app.services.dayone_import import DirectoryPhotoSource

    source = DirectoryPhotoSource(tmp_path)
    with pytest.raises(KeyError):
        source.read("photos/does-not-exist.jpeg")


def test_run_json_import_job_reads_json_and_photos_from_disk(
    db_session, test_session_factory, photo_journal, tmp_path
):
    from app.models import ImportJob
    from app.services.dayone_import import run_json_import_job

    entry = _entry_json(
        uuid="uuid-json-only",
        photos=[{"identifier": "x", "md5": "11111111111111111111111111111111", "type": "jpeg", "filename": "a.jpg", "date": None}],
    )
    json_path = tmp_path / "staged.json"
    json_path.write_text(json.dumps({"metadata": {}, "entries": [entry]}))

    photos_dir = tmp_path / "import-data"
    (photos_dir / "photos").mkdir(parents=True)
    (photos_dir / "photos" / "11111111111111111111111111111111.jpeg").write_bytes(
        make_jpeg_bytes(date="2024:05:01 12:00:00")
    )

    job = ImportJob(journal_id=photo_journal.id, source_filename="staged.json", status="pending")
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    run_json_import_job(job.id, json_path, photos_dir, test_session_factory)

    db_session.refresh(job)
    assert job.status == "done"
    assert job.processed_entries == 1
    assert not json_path.exists()  # the staged JSON is cleaned up...
    assert photos_dir.exists()  # ...but the user's own photos_dir is left alone

    imported = db_session.query(Entry).filter_by(day_one_uuid="uuid-json-only").one()
    assert len(imported.photos) == 1
    assert imported.photos[0].day_one_md5 == "11111111111111111111111111111111"


def test_run_json_import_job_missing_photo_on_disk_is_skipped_not_fatal(
    db_session, test_session_factory, photo_journal, tmp_path
):
    from app.models import ImportJob
    from app.services.dayone_import import run_json_import_job

    entry = _entry_json(
        uuid="uuid-missing-photo",
        photos=[{"identifier": "x", "md5": "nopehere", "type": "jpeg", "filename": "a.jpg", "date": None}],
    )
    json_path = tmp_path / "staged.json"
    json_path.write_text(json.dumps({"metadata": {}, "entries": [entry]}))
    photos_dir = tmp_path / "import-data"  # deliberately never created

    job = ImportJob(journal_id=photo_journal.id, source_filename="staged.json", status="pending")
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    run_json_import_job(job.id, json_path, photos_dir, test_session_factory)

    db_session.refresh(job)
    assert job.status == "done"  # a missing photo is a warning, not a job failure
    imported = db_session.query(Entry).filter_by(day_one_uuid="uuid-missing-photo").one()
    assert imported.photos == []


def test_start_dayone_json_import_endpoint_accepts_journal_and_json_file(authed_client, text_journal):
    payload = json.dumps({"metadata": {}, "entries": []}).encode()
    r = authed_client.post(
        "/api/import/dayone/json",
        data={"journal_id": str(text_journal.id)},
        files={"file": ("export.json", payload, "application/json")},
    )
    assert r.status_code == 202
    job_id = r.json()["id"]

    status_r = authed_client.get(f"/api/import/{job_id}")
    assert status_r.status_code == 200
    assert status_r.json()["status"] in ("pending", "running", "done")


def test_start_dayone_json_import_unknown_journal_404(authed_client):
    payload = json.dumps({"metadata": {}, "entries": []}).encode()
    r = authed_client.post(
        "/api/import/dayone/json",
        data={"journal_id": "999999"},
        files={"file": ("export.json", payload, "application/json")},
    )
    assert r.status_code == 404




def test_import_entry_counts_skipped_audio_and_video(db_session, text_journal):
    entry_json = _entry_json(audios=[{"identifier": "a"}], videos=[{"identifier": "v"}])

    result = import_entry(db_session, text_journal.id, entry_json, _make_zip([]))

    assert result.created
    assert result.skipped_media == 2
