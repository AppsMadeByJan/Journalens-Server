"""
Geocoding against a Photon server (PHOTON_URL, see app/config.py) — a public
one or your own. Two directions:

- reverse(lat, lon):  GPS from a photo -> a readable place name.
- search(query):      a typed place name -> candidate coordinates.

Without PHOTON_URL, or when the server doesn't answer, both just return
nothing: a place name is never worth failing an upload over.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GeocodeResult:
    latitude: float
    longitude: float
    display_name: str
    locality: str | None
    country: str | None
    country_code: str | None  # ISO 3166-1 alpha-2, e.g. "nl" — Photon returns it lowercase
    raw: dict


def _label_from_properties(props: dict) -> str:
    """Photon returns structured address parts, not one ready-made label —
    build something readable, preferring a named place over a bare street address."""
    name = props.get("name")
    street_bits = " ".join(p for p in [props.get("street"), props.get("housenumber")] if p)
    city = props.get("city") or props.get("locality")
    country = props.get("country")

    parts: list[str] = []
    if name and name != city:
        parts.append(name)
    if street_bits and street_bits != name:
        parts.append(street_bits)
    if city and city not in parts:
        parts.append(city)
    if not parts and country:
        parts.append(country)

    return ", ".join(parts) if parts else "Onbekende locatie"


def _feature_to_result(feature: dict) -> GeocodeResult:
    props = feature.get("properties", {})
    lon, lat = feature["geometry"]["coordinates"][:2]
    return GeocodeResult(
        latitude=lat,
        longitude=lon,
        display_name=_label_from_properties(props),
        locality=props.get("city") or props.get("locality"),
        country=props.get("country"),
        country_code=props.get("countrycode"),
        raw=feature,
    )


def _features(path: str, params: dict) -> list[dict]:
    base = get_settings().photon_url
    if not base:
        return []
    try:
        resp = httpx.get(f"{base}{path}", params=params, headers={"User-Agent": "journalens-server"}, timeout=10)
        resp.raise_for_status()
        return resp.json().get("features", [])
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Photon request failed: %s", exc)
        return []


def reverse_geocode(latitude: float, longitude: float) -> GeocodeResult | None:
    features = _features("/reverse", {"lon": longitude, "lat": latitude})
    return _feature_to_result(features[0]) if features else None


def search_locations(query: str, limit: int = 5) -> list[GeocodeResult]:
    return [_feature_to_result(f) for f in _features("/api", {"q": query, "limit": limit})]
