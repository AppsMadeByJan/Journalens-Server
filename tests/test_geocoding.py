import httpx
import pytest

from app.config import get_settings
from app.services.geocoding import reverse_geocode, search_locations


def _feature(**props) -> dict:
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [props.pop("lon"), props.pop("lat")]},
        "properties": props,
    }


def test_reverse_geocode_returns_readable_result(respx_mock):
    settings = get_settings()
    feature = _feature(
        lon=4.352500000000000,
        lat=50.84670000000000,
        street="Grote Markt",
        housenumber="1-3",
        city="Brussels",
        country="Belgium",
        countrycode="be",
    )
    respx_mock.get(f"{settings.photon_url}/reverse").mock(
        return_value=httpx.Response(200, json={"type": "FeatureCollection", "features": [feature]})
    )

    result = reverse_geocode(50.84670000000000, 4.352500000000000)

    assert result is not None
    assert result.latitude == pytest.approx(50.84670000000000)
    assert result.longitude == pytest.approx(4.352500000000000)
    assert "Grote Markt 1-3" in result.display_name
    assert result.locality == "Brussels"
    assert result.country == "Belgium"
    assert result.country_code == "be"


def test_reverse_geocode_no_match_returns_none(respx_mock):
    settings = get_settings()
    respx_mock.get(f"{settings.photon_url}/reverse").mock(
        return_value=httpx.Response(200, json={"type": "FeatureCollection", "features": []})
    )

    assert reverse_geocode(0.0, 0.0) is None


def test_reverse_geocode_prefers_named_place_over_street(respx_mock):
    settings = get_settings()
    feature = _feature(
        lon=5.121310234069824,
        lat=52.09069442749023,
        name="Voorbeeldmuseum",
        street="Some street",
        housenumber="1",
        city="Utrecht",
        country="Nederland",
    )
    respx_mock.get(f"{settings.photon_url}/reverse").mock(
        return_value=httpx.Response(200, json={"type": "FeatureCollection", "features": [feature]})
    )

    result = reverse_geocode(52.09069442749023, 5.121310234069824)

    assert result.display_name.startswith("Voorbeeldmuseum")


def test_reverse_geocode_falls_back_to_country_when_nothing_else_known(respx_mock):
    settings = get_settings()
    feature = _feature(lon=1.0, lat=1.0, country="Nederland")
    respx_mock.get(f"{settings.photon_url}/reverse").mock(
        return_value=httpx.Response(200, json={"type": "FeatureCollection", "features": [feature]})
    )

    result = reverse_geocode(1.0, 1.0)

    assert result.display_name == "Nederland"


def test_search_locations_returns_multiple_candidates(respx_mock):
    settings = get_settings()
    features = [
        _feature(lon=4.9, lat=52.37, name="Amsterdam Centraal", city="Amsterdam", country="Nederland"),
        _feature(lon=4.48, lat=51.92, name="Rotterdam Centraal", city="Rotterdam", country="Nederland"),
    ]
    respx_mock.get(f"{settings.photon_url}/api").mock(
        return_value=httpx.Response(200, json={"type": "FeatureCollection", "features": features})
    )

    results = search_locations("Centraal")

    assert len(results) == 2
    assert results[0].display_name.startswith("Amsterdam Centraal")
    assert results[1].display_name.startswith("Rotterdam Centraal")


def test_search_locations_no_results(respx_mock):
    settings = get_settings()
    respx_mock.get(f"{settings.photon_url}/api").mock(
        return_value=httpx.Response(200, json={"type": "FeatureCollection", "features": []})
    )

    assert search_locations("nonexistent place xyz") == []


def test_without_photon_url_nothing_is_called(monkeypatch, respx_mock):
    monkeypatch.setattr(get_settings(), "photon_url", "")

    assert reverse_geocode(1.0, 1.0) is None
    assert search_locations("Centraal") == []


def test_unreachable_photon_is_not_an_error(respx_mock):
    settings = get_settings()
    respx_mock.get(f"{settings.photon_url}/reverse").mock(side_effect=httpx.ConnectError("down"))
    respx_mock.get(f"{settings.photon_url}/api").mock(return_value=httpx.Response(503))

    assert reverse_geocode(1.0, 1.0) is None
    assert search_locations("Centraal") == []
