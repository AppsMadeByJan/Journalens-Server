"""
Historical weather for the entry-detail status bar, from Open-Meteo's free
archive API (no API key needed). Only the entry's coordinates and date are sent.

Fetched lazily and cached permanently on the Entry the first time it's
viewed with a location set (see get_entry() in routers/entries.py) — a
day's historical weather never changes, so there's no reason to ever
re-fetch, and doing it lazily-on-view (rather than at import/creation time)
keeps a bulk Day One import from hammering an external API per entry.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import httpx

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"

# WMO weather codes (the set Open-Meteo's `weathercode` uses) collapsed onto
# the 8 icons in /import-icons: clear, partly-cloudy, cloud, fog, drizzle,
# rain, snow, thunderstorm.
_CODE_TO_ICON: dict[int, str] = {
    0: "clear",
    1: "partly-cloudy",
    2: "partly-cloudy",
    3: "cloud",
    45: "fog",
    48: "fog",
    51: "drizzle",
    53: "drizzle",
    55: "drizzle",
    56: "drizzle",
    57: "drizzle",
    61: "rain",
    63: "rain",
    65: "rain",
    66: "rain",
    67: "rain",
    71: "snow",
    73: "snow",
    75: "snow",
    77: "snow",
    80: "rain",
    81: "rain",
    82: "rain",
    85: "snow",
    86: "snow",
    95: "thunderstorm",
    96: "thunderstorm",
    99: "thunderstorm",
}


def weather_icon_for_code(code: int | None) -> str | None:
    if code is None:
        return None
    return _CODE_TO_ICON.get(code)


@dataclass(frozen=True)
class WeatherResult:
    code: int
    temperature: float  # daily mean, Celsius


def fetch_weather(latitude: float, longitude: float, on_date: date) -> WeatherResult | None:
    """None on any failure (network, no data for that date/place yet, ...) —
    weather is a nice-to-have, never worth failing an entry view over."""
    try:
        resp = httpx.get(
            ARCHIVE_URL,
            params={
                "latitude": latitude,
                "longitude": longitude,
                "start_date": on_date.isoformat(),
                "end_date": on_date.isoformat(),
                "daily": "weathercode,temperature_2m_mean",
                "timezone": "auto",
            },
            timeout=10,
        )
        resp.raise_for_status()
        daily = resp.json().get("daily", {})
        codes = daily.get("weathercode") or []
        temps = daily.get("temperature_2m_mean") or []
        if not codes or not temps or codes[0] is None or temps[0] is None:
            return None
        return WeatherResult(code=int(codes[0]), temperature=float(temps[0]))
    except (httpx.HTTPError, ValueError, KeyError, IndexError):
        return None
