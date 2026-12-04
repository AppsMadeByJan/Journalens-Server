import httpx

from app.config import get_settings
from app.models import Location


def _make_location(db_session, **overrides) -> Location:
    defaults = dict(latitude=52.0, longitude=5.0, display_name="Ergens", locality="Stad", country="NL")
    defaults.update(overrides)
    loc = Location(**defaults)
    db_session.add(loc)
    db_session.commit()
    db_session.refresh(loc)
    return loc


def test_get_location_resolves_alias_to_canonical(authed_client, db_session):
    canonical = _make_location(db_session, display_name="Café")
    alias = _make_location(db_session, display_name="Café ingang", merged_into_id=canonical.id)

    for query_id in (canonical.id, alias.id):
        r = authed_client.get(f"/api/locations/{query_id}")
        assert r.status_code == 200
        assert r.json()["id"] == canonical.id


def test_get_location_unknown_404(authed_client):
    assert authed_client.get("/api/locations/999999").status_code == 404


def test_list_locations_excludes_merged_by_default(authed_client, db_session):
    a = _make_location(db_session, display_name="A")
    b = _make_location(db_session, display_name="B", latitude=52.1)
    b.merged_into_id = a.id
    db_session.add(b)
    db_session.commit()

    r = authed_client.get("/api/locations")
    assert r.status_code == 200
    ids = [loc["id"] for loc in r.json()]
    assert a.id in ids
    assert b.id not in ids

    r = authed_client.get("/api/locations?include_merged=true")
    ids = [loc["id"] for loc in r.json()]
    assert b.id in ids


def test_rename_location_sets_custom_name(authed_client, db_session):
    loc = _make_location(db_session)
    r = authed_client.patch(f"/api/locations/{loc.id}", json={"custom_name": "Thuis"})
    assert r.status_code == 200
    assert r.json()["custom_name"] == "Thuis"
    assert r.json()["label"] == "Thuis"


def test_excluded_from_stats_toggle_does_not_clobber_custom_name(authed_client, db_session):
    """A stats-only PATCH (the settings-page toggle) and a rename-only PATCH
    must each leave the other field alone — see the exclude_unset handling
    in the rename_location endpoint."""
    loc = _make_location(db_session, custom_name="Thuis")

    r = authed_client.patch(f"/api/locations/{loc.id}", json={"excluded_from_stats": True})
    assert r.status_code == 200
    body = r.json()
    assert body["excluded_from_stats"] is True
    assert body["custom_name"] == "Thuis"

    r = authed_client.patch(f"/api/locations/{loc.id}", json={"custom_name": "Thuisbasis"})
    assert r.status_code == 200
    body = r.json()
    assert body["custom_name"] == "Thuisbasis"
    assert body["excluded_from_stats"] is True


def test_merge_two_locations(authed_client, db_session):
    a = _make_location(db_session, display_name="A")
    b = _make_location(db_session, display_name="B", latitude=52.2)

    r = authed_client.post(f"/api/locations/{b.id}/merge", json={"into_id": a.id})
    assert r.status_code == 200
    assert r.json()["merged_into_id"] == a.id

    r = authed_client.post(f"/api/locations/{b.id}/unmerge")
    assert r.status_code == 200
    assert r.json()["merged_into_id"] is None


def test_merge_into_self_is_rejected(authed_client, db_session):
    a = _make_location(db_session)
    r = authed_client.post(f"/api/locations/{a.id}/merge", json={"into_id": a.id})
    assert r.status_code == 400


def test_search_locations_proxies_photon(authed_client, respx_mock):
    settings = get_settings()
    respx_mock.get(f"{settings.photon_url}/api").mock(
        return_value=httpx.Response(
            200,
            json={
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [4.9, 52.37]},
                        "properties": {"name": "Amsterdam Centraal", "city": "Amsterdam", "country": "Nederland"},
                    }
                ],
            },
        )
    )

    r = authed_client.get("/api/locations/search?q=Centraal")
    assert r.status_code == 200
    assert r.json()[0]["display_name"].startswith("Amsterdam Centraal")
